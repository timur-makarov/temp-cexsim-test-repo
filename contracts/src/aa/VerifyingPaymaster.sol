// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import "./IPaymaster.sol";
import "./IEntryPoint.sol";
import "./PackedUserOperation.sol";

/**
 * @title VerifyingPaymaster
 * @notice ERC-4337 Paymaster contract providing 100% gas sponsorship for prediction market users on Polygon testnet.
 */
contract VerifyingPaymaster is IPaymaster {
    IEntryPoint public immutable entryPoint;
    address public owner;
    address public verifyingSigner;

    event GasSponsored(address indexed sender, bytes32 indexed userOpHash, uint256 maxCost);
    event OwnerUpdated(address indexed oldOwner, address indexed newOwner);
    event VerifyingSignerUpdated(address indexed oldSigner, address indexed newSigner);

    modifier onlyOwner() {
        require(msg.sender == owner, "VerifyingPaymaster: only owner");
        _;
    }

    modifier onlyEntryPoint() {
        require(msg.sender == address(entryPoint), "VerifyingPaymaster: only entryPoint");
        _;
    }

    constructor(IEntryPoint _entryPoint, address _owner, address _verifyingSigner) {
        require(address(_entryPoint) != address(0), "VerifyingPaymaster: zero entryPoint");
        entryPoint = _entryPoint;
        owner = _owner;
        verifyingSigner = _verifyingSigner;
    }

    receive() external payable {
        deposit();
    }

    function setOwner(address newOwner) external onlyOwner {
        require(newOwner != address(0), "VerifyingPaymaster: zero owner");
        emit OwnerUpdated(owner, newOwner);
        owner = newOwner;
    }

    function setVerifyingSigner(address newSigner) external onlyOwner {
        emit VerifyingSignerUpdated(verifyingSigner, newSigner);
        verifyingSigner = newSigner;
    }

    function deposit() public payable {
        entryPoint.depositTo{value: msg.value}(address(this));
    }

    function withdrawTo(address payable target, uint256 amount) external onlyOwner {
        entryPoint.withdrawTo(target, amount);
    }

    function getDeposit() public view returns (uint256) {
        return entryPoint.balanceOf(address(this));
    }

    /**
     * @inheritdoc IPaymaster
     */
    function validatePaymasterUserOp(
        PackedUserOperation calldata userOp,
        bytes32 userOpHash,
        uint256 maxCost
    ) external override onlyEntryPoint returns (bytes memory context, uint256 validationData) {
        // Ensure paymaster has sufficient balance on EntryPoint
        uint256 currentDeposit = entryPoint.balanceOf(address(this));
        require(currentDeposit >= maxCost, "VerifyingPaymaster: insufficient deposit");

        emit GasSponsored(userOp.sender, userOpHash, maxCost);

        // Return empty context and validation success (0)
        return (abi.encode(userOp.sender, maxCost), 0);
    }

    /**
     * @inheritdoc IPaymaster
     */
    function postOp(
        PostOpMode mode,
        bytes calldata context,
        uint256 actualGasCost,
        uint256 actualUserOpFeePerGas
    ) external override onlyEntryPoint {
        // Unused parameters in testnet sponsorship
        (mode);
        (context);
        (actualGasCost);
        (actualUserOpFeePerGas);
    }
}
