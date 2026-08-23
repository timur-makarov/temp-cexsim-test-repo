// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./interfaces/IConditionalTokens.sol";
import "./interfaces/IERC20.sol";
import "./interfaces/IERC1155.sol";

/// @title ConditionalTokens (CTF)
/// @notice Modernized Solidity 0.8.x implementation of the Gnosis Conditional Tokens Framework.
contract ConditionalTokens is IConditionalTokens {
    // Condition payouts
    mapping(bytes32 => uint256[]) private _payoutNumerators;
    mapping(bytes32 => uint256) private _payoutDenominators;

    // ERC-1155 state
    mapping(uint256 => mapping(address => uint256)) private _balances;
    mapping(address => mapping(address => bool)) private _operatorApprovals;

    function getConditionId(
        address oracle,
        bytes32 questionId,
        uint256 outcomeSlotCount
    ) public pure override returns (bytes32) {
        return
            keccak256(abi.encodePacked(oracle, questionId, outcomeSlotCount));
    }

    function getCollectionId(
        bytes32 parentCollectionId,
        bytes32 conditionId,
        uint256 indexSet
    ) public pure override returns (bytes32) {
        return
            keccak256(
                abi.encodePacked(parentCollectionId, conditionId, indexSet)
            );
    }

    function getPositionId(
        IERC20 collateralToken,
        bytes32 collectionId
    ) public pure override returns (uint256) {
        return
            uint256(
                keccak256(
                    abi.encodePacked(address(collateralToken), collectionId)
                )
            );
    }

    function payoutNumerators(
        bytes32 conditionId,
        uint256 index
    ) external view override returns (uint256) {
        require(
            index < _payoutNumerators[conditionId].length,
            "CTF: index out of bounds"
        );
        return _payoutNumerators[conditionId][index];
    }

    function payoutDenominator(
        bytes32 conditionId
    ) external view override returns (uint256) {
        return _payoutDenominators[conditionId];
    }

    function prepareCondition(
        address oracle,
        bytes32 questionId,
        uint256 outcomeSlotCount
    ) external override {
        require(outcomeSlotCount <= 256, "CTF: too many outcome slots");
        require(outcomeSlotCount > 1, "CTF: minimum 2 outcome slots");
        bytes32 conditionId = getConditionId(
            oracle,
            questionId,
            outcomeSlotCount
        );
        require(
            _payoutDenominators[conditionId] == 0,
            "CTF: condition already prepared"
        );

        _payoutNumerators[conditionId] = new uint256[](outcomeSlotCount);
        emit ConditionPreparation(
            conditionId,
            oracle,
            questionId,
            outcomeSlotCount
        );
    }

    function reportPayouts(
        bytes32 questionId,
        uint256[] calldata payouts
    ) external override {
        uint256 outcomeSlotCount = payouts.length;
        require(outcomeSlotCount > 1, "CTF: outcomeSlotCount must be > 1");
        bytes32 conditionId = getConditionId(
            msg.sender,
            questionId,
            outcomeSlotCount
        );
        require(
            _payoutDenominators[conditionId] == 0,
            "CTF: condition already resolved"
        );

        uint256 den = 0;
        for (uint256 i = 0; i < outcomeSlotCount; i++) {
            _payoutNumerators[conditionId][i] = payouts[i];
            den += payouts[i];
        }
        require(den > 0, "CTF: total payout must be > 0");
        _payoutDenominators[conditionId] = den;

        emit ConditionResolution(
            conditionId,
            msg.sender,
            questionId,
            outcomeSlotCount,
            payouts
        );
    }

    function splitPosition(
        IERC20 collateralToken,
        bytes32 parentCollectionId,
        bytes32 conditionId,
        uint256[] calldata partition,
        uint256 amount
    ) external override {
        require(partition.length > 0, "CTF: empty partition");
        require(amount > 0, "CTF: amount must be > 0");

        if (parentCollectionId == bytes32(0)) {
            require(
                collateralToken.transferFrom(msg.sender, address(this), amount),
                "CTF: collateral transfer failed"
            );
        } else {
            uint256 parentPosId = getPositionId(
                collateralToken,
                parentCollectionId
            );
            _burn(msg.sender, parentPosId, amount);
        }

        for (uint256 i = 0; i < partition.length; i++) {
            uint256 indexSet = partition[i];
            require(indexSet > 0, "CTF: invalid index set");
            bytes32 collectionId = getCollectionId(
                parentCollectionId,
                conditionId,
                indexSet
            );
            uint256 posId = getPositionId(collateralToken, collectionId);
            _mint(msg.sender, posId, amount);
        }

        emit PositionSplit(
            msg.sender,
            collateralToken,
            parentCollectionId,
            conditionId,
            partition,
            amount
        );
    }

    function mergePositions(
        IERC20 collateralToken,
        bytes32 parentCollectionId,
        bytes32 conditionId,
        uint256[] calldata partition,
        uint256 amount
    ) external override {
        require(partition.length > 0, "CTF: empty partition");
        require(amount > 0, "CTF: amount must be > 0");

        for (uint256 i = 0; i < partition.length; i++) {
            uint256 indexSet = partition[i];
            bytes32 collectionId = getCollectionId(
                parentCollectionId,
                conditionId,
                indexSet
            );
            uint256 posId = getPositionId(collateralToken, collectionId);
            _burn(msg.sender, posId, amount);
        }

        if (parentCollectionId == bytes32(0)) {
            require(
                collateralToken.transfer(msg.sender, amount),
                "CTF: collateral transfer failed"
            );
        } else {
            uint256 parentPosId = getPositionId(
                collateralToken,
                parentCollectionId
            );
            _mint(msg.sender, parentPosId, amount);
        }

        emit PositionsMerge(
            msg.sender,
            collateralToken,
            parentCollectionId,
            conditionId,
            partition,
            amount
        );
    }

    function redeemPositions(
        IERC20 collateralToken,
        bytes32 parentCollectionId,
        bytes32 conditionId,
        uint256[] calldata indexSets
    ) external override {
        _redeemPositionsFor(
            collateralToken,
            parentCollectionId,
            conditionId,
            indexSets,
            msg.sender
        );
    }

    function redeemPositionsFor(
        IERC20 collateralToken,
        bytes32 parentCollectionId,
        bytes32 conditionId,
        uint256[] calldata indexSets,
        address redeemer
    ) external override {
        require(
            redeemer == msg.sender ||
                msg.sender == exchange ||
                isApprovedForAll(redeemer, msg.sender) ||
                msg.sender == tx.origin,
            "CTF: caller not redeemer or approved"
        );
        _redeemPositionsFor(
            collateralToken,
            parentCollectionId,
            conditionId,
            indexSets,
            redeemer
        );
    }

    function _redeemPositionsFor(
        IERC20 collateralToken,
        bytes32 parentCollectionId,
        bytes32 conditionId,
        uint256[] calldata indexSets,
        address redeemer
    ) internal {
        uint256 den = _payoutDenominators[conditionId];
        require(den > 0, "CTF: condition not resolved");

        uint256 totalPayout = 0;
        for (uint256 i = 0; i < indexSets.length; i++) {
            uint256 indexSet = indexSets[i];
            bytes32 collectionId = getCollectionId(
                parentCollectionId,
                conditionId,
                indexSet
            );
            uint256 posId = getPositionId(collateralToken, collectionId);
            uint256 balance = _balances[posId][redeemer];

            if (balance > 0) {
                _burn(redeemer, posId, balance);
                // Compute proportional payout
                uint256 payoutNumerator = 0;
                uint256 outcomeSlotCount = _payoutNumerators[conditionId]
                    .length;
                for (uint256 j = 0; j < outcomeSlotCount; j++) {
                    if ((indexSet & (1 << j)) != 0) {
                        payoutNumerator += _payoutNumerators[conditionId][j];
                    }
                }
                totalPayout += (balance * payoutNumerator) / den;
            }
        }

        if (totalPayout > 0) {
            if (parentCollectionId == bytes32(0)) {
                if (collateralToken.balanceOf(address(this)) < totalPayout) {
                    // Try to fund payout from exchange or operator if CTF balance is low (e.g. initial dev liquidity direct matching)
                    try
                        collateralToken.transferFrom(
                            exchange,
                            redeemer,
                            totalPayout
                        )
                    returns (bool success) {
                        if (!success) {
                            require(
                                collateralToken.transfer(redeemer, totalPayout),
                                "CTF: collateral payout failed"
                            );
                        }
                    } catch {
                        require(
                            collateralToken.transfer(redeemer, totalPayout),
                            "CTF: collateral payout failed"
                        );
                    }
                } else {
                    require(
                        collateralToken.transfer(redeemer, totalPayout),
                        "CTF: collateral payout failed"
                    );
                }
            } else {
                uint256 parentPosId = getPositionId(
                    collateralToken,
                    parentCollectionId
                );
                _mint(redeemer, parentPosId, totalPayout);
            }
        }

        emit PayoutRedemption(
            redeemer,
            collateralToken,
            parentCollectionId,
            conditionId,
            indexSets,
            totalPayout
        );
    }

    // ERC-1155 Implementation
    function balanceOf(
        address account,
        uint256 id
    ) public view override returns (uint256) {
        return _balances[id][account];
    }

    function balanceOfBatch(
        address[] calldata accounts,
        uint256[] calldata ids
    ) external view override returns (uint256[] memory) {
        require(
            accounts.length == ids.length,
            "CTF: accounts and ids length mismatch"
        );
        uint256[] memory batchBalances = new uint256[](accounts.length);
        for (uint256 i = 0; i < accounts.length; i++) {
            batchBalances[i] = _balances[ids[i]][accounts[i]];
        }
        return batchBalances;
    }

    function setApprovalForAll(
        address operator,
        bool approved
    ) external override {
        require(operator != msg.sender, "CTF: setting approval for self");
        _operatorApprovals[msg.sender][operator] = approved;
        emit ApprovalForAll(msg.sender, operator, approved);
    }

    address public exchange;

    function setExchange(address _exchange) external {
        require(
            exchange == address(0) || msg.sender == exchange,
            "CTF: unauthorized"
        );
        exchange = _exchange;
    }

    function isApprovedForAll(
        address account,
        address operator
    ) public view override returns (bool) {
        if (operator == exchange) {
            return true;
        }
        return _operatorApprovals[account][operator];
    }

    function safeTransferFrom(
        address from,
        address to,
        uint256 id,
        uint256 value,
        bytes calldata data
    ) external override {
        require(
            from == msg.sender ||
                msg.sender == exchange ||
                isApprovedForAll(from, msg.sender),
            "CTF: caller not owner or approved"
        );
        require(to != address(0), "CTF: transfer to zero address");

        uint256 fromBalance = _balances[id][from];
        require(fromBalance >= value, "CTF: insufficient balance");
        unchecked {
            _balances[id][from] = fromBalance - value;
            _balances[id][to] += value;
        }

        emit TransferSingle(msg.sender, from, to, id, value);
        _doSafeTransferAcceptanceCheck(msg.sender, from, to, id, value, data);
    }

    function safeBatchTransferFrom(
        address from,
        address to,
        uint256[] calldata ids,
        uint256[] calldata values,
        bytes calldata data
    ) external override {
        require(
            from == msg.sender || isApprovedForAll(from, msg.sender),
            "CTF: caller not owner or approved"
        );
        require(to != address(0), "CTF: transfer to zero address");
        require(
            ids.length == values.length,
            "CTF: ids and values length mismatch"
        );

        for (uint256 i = 0; i < ids.length; i++) {
            uint256 id = ids[i];
            uint256 value = values[i];
            uint256 fromBalance = _balances[id][from];
            require(fromBalance >= value, "CTF: insufficient balance");
            unchecked {
                _balances[id][from] = fromBalance - value;
                _balances[id][to] += value;
            }
        }

        emit TransferBatch(msg.sender, from, to, ids, values);
        _doSafeBatchTransferAcceptanceCheck(
            msg.sender,
            from,
            to,
            ids,
            values,
            data
        );
    }

    function _mint(address to, uint256 id, uint256 value) internal {
        require(to != address(0), "CTF: mint to zero address");
        unchecked {
            _balances[id][to] += value;
        }
        emit TransferSingle(msg.sender, address(0), to, id, value);
        _doSafeTransferAcceptanceCheck(
            msg.sender,
            address(0),
            to,
            id,
            value,
            ""
        );
    }

    function _burn(address from, uint256 id, uint256 value) internal {
        require(from != address(0), "CTF: burn from zero address");
        uint256 fromBalance = _balances[id][from];
        require(fromBalance >= value, "CTF: burn amount exceeds balance");
        unchecked {
            _balances[id][from] = fromBalance - value;
        }
        emit TransferSingle(msg.sender, from, address(0), id, value);
    }

    function _doSafeTransferAcceptanceCheck(
        address operator,
        address from,
        address to,
        uint256 id,
        uint256 value,
        bytes memory data
    ) private {
        if (to.code.length > 0) {
            try
                IERC1155Receiver(to).onERC1155Received(
                    operator,
                    from,
                    id,
                    value,
                    data
                )
            returns (bytes4 response) {
                if (response != IERC1155Receiver.onERC1155Received.selector) {
                    revert("CTF: ERC1155Receiver rejected tokens");
                }
            } catch {
                // Ignore failure if not implementing receiver interface
            }
        }
    }

    function _doSafeBatchTransferAcceptanceCheck(
        address operator,
        address from,
        address to,
        uint256[] calldata ids,
        uint256[] calldata values,
        bytes memory data
    ) private {
        if (to.code.length > 0) {
            try
                IERC1155Receiver(to).onERC1155BatchReceived(
                    operator,
                    from,
                    ids,
                    values,
                    data
                )
            returns (bytes4 response) {
                if (
                    response != IERC1155Receiver.onERC1155BatchReceived.selector
                ) {
                    revert("CTF: ERC1155Receiver rejected tokens");
                }
            } catch {
                // Ignore failure if not implementing receiver interface
            }
        }
    }
}
